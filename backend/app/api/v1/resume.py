"""
SmartHire AI — Resume API Router

Endpoints:
    POST   /resume/upload              Upload PDF → S3 → Celery task
    GET    /resume/list                Paginated list of user's resumes
    GET    /resume/task/{task_id}/status Poll Celery processing status
    GET    /resume/{resume_id}         Full resume with parsed data
    DELETE /resume/{resume_id}         Delete resume + S3 object
    GET    /resume/{resume_id}/download Authenticated private file download
    GET    /resume/{resume_id}/file    Stream the private resume PDF

Route ordering note: all static/fixed-prefix paths (e.g. /list,
/task/{task_id}/status) MUST be registered before wildcard /{resume_id}
routes, otherwise FastAPI will greedily match the wildcard first and
return 422 Unprocessable Entity for the static paths.
"""

import asyncio
import uuid
from urllib.parse import quote

import structlog
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.blob_client import (
    build_resume_key,
    delete_file,
    download_bytes,
    upload_bytes,
)
from app.core.database import get_db
from app.core.rate_limiter import RATE_LIMIT_UPLOAD, limiter
from app.core.security import get_current_user_id
from app.models.resume import Resume
from app.schemas.resume import (
    DownloadUrlResponse,
    PaginatedResumes,
    ResumeResponse,
    ResumeSummary,
    ResumeUploadResponse,
    TailorExportRequest,
    TailorPreviewRequest,
    TailorPreviewResponse,
    TailorRequest,
    TailorResponse,
    TaskStatusResponse,
)
from app.workers.celery_app import celery_app
from app.workers.tasks import process_resume_upload

logger = structlog.get_logger(__name__)

router = APIRouter()

# ── Helpers ───────────────────────────────────────────────────────────────────

async def _get_resume_or_404(
    db: AsyncSession, resume_id: str, user_id: str
) -> Resume:
    """Fetch a resume owned by the given user, or raise 404."""
    result = await db.execute(
        select(Resume).where(
            Resume.id == resume_id,
            Resume.user_id == user_id,
        )
    )
    resume = result.scalar_one_or_none()
    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resume not found",
        )
    return resume


# ── Endpoints ─────────────────────────────────────────────────────────────────
# IMPORTANT: static/fixed paths must come before wildcard /{resume_id} routes.

@router.post(
    "/upload",
    response_model=ResumeUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a PDF resume",
)
@limiter.limit(RATE_LIMIT_UPLOAD)
async def upload_resume(
    request: Request,
    file: UploadFile = File(..., description="PDF file, max 10 MB"),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> ResumeUploadResponse:
    """
    Upload a PDF resume file.

    - Validates MIME type (must be application/pdf) and file size (max 10 MB)
    - Uploads the PDF to private Vercel Blob storage
    - Creates a resume record in the database (status: pending)
    - Dispatches a Celery task to process the resume asynchronously
    - Returns a task_id for status polling via GET /resume/task/{task_id}/status
    """
    from app.core.config import settings

    DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ext = (file.filename or "").lower().rsplit(".", 1)[-1] if "." in (file.filename or "") else ""
    inferred_type = DOCX_MIME if ext == "docx" else (file.content_type or "application/pdf")

    # Validate content type
    if file.content_type not in settings.ALLOWED_CONTENT_TYPES and inferred_type != DOCX_MIME:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Only PDF and DOCX files are accepted. Received: {file.content_type}",
        )

    # Read file bytes and validate size
    file_bytes = await file.read()
    file_size = len(file_bytes)

    if file_size > settings.MAX_UPLOAD_SIZE_BYTES:
        max_mb = settings.MAX_UPLOAD_SIZE_BYTES / (1024 * 1024)
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of {max_mb:.0f} MB",
        )

    if file_size == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )

    # Build S3 key and upload
    safe_filename = (file.filename or "resume.pdf").replace(" ", "_")
    s3_key = build_resume_key(user_id, safe_filename)
    upload_mime = DOCX_MIME if (inferred_type == DOCX_MIME or safe_filename.lower().endswith(".docx")) else "application/pdf"

    try:
        upload_bytes(file_bytes, s3_key, content_type=upload_mime)
    except RuntimeError as e:
        logger.error("S3 upload failed during resume upload", error=str(e), user_id=user_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="File storage service unavailable. Please try again.",
        )

    # Create resume record
    resume = Resume(
        id=uuid.uuid4(),
        user_id=user_id,
        filename=safe_filename,
        s3_key=s3_key,
        file_size=file_size,
        status="pending",
    )
    db.add(resume)
    await db.flush()
    await db.refresh(resume)

    # Dispatch Celery task
    task = process_resume_upload.delay(str(resume.id))
    resume.celery_task_id = task.id
    await db.flush()

    from app.services.analytics_service import analytics_service
    await analytics_service.invalidate_user_cache(user_id)

    logger.info(
        "Resume upload accepted",
        resume_id=str(resume.id),
        task_id=task.id,
        user_id=user_id,
        filename=safe_filename,
        size_kb=file_size // 1024,
    )

    return ResumeUploadResponse(
        resume_id=resume.id,
        task_id=task.id,
        status="pending",
        message="Resume uploaded successfully. Processing has started.",
    )


# ── Static paths BEFORE /{resume_id} wildcard ─────────────────────────────────

@router.get(
    "/list",
    response_model=PaginatedResumes,
    summary="List all resumes for the current user",
)
async def list_resumes(
    page: int = 1,
    page_size: int = 10,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResumes:
    """Return a paginated list of the user's uploaded resumes."""
    from app.core.config import settings

    page_size = min(page_size, settings.MAX_PAGE_SIZE)
    offset = (page - 1) * page_size

    # Total count
    count_result = await db.execute(
        select(func.count(Resume.id)).where(Resume.user_id == user_id)
    )
    total = int(count_result.scalar() or 0)

    # Paginated items
    result = await db.execute(
        select(Resume)
        .where(Resume.user_id == user_id)
        .order_by(Resume.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    resumes = result.scalars().all()

    return PaginatedResumes(
        items=[ResumeSummary.model_validate(r) for r in resumes],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/task/{task_id}/status",
    response_model=TaskStatusResponse,
    summary="Poll Celery task status for resume processing",
)
async def get_task_status(
    task_id: str,
    user_id: str = Depends(get_current_user_id),
) -> TaskStatusResponse:
    """Poll the status of an async resume processing task."""
    task_result = celery_app.AsyncResult(task_id)
    state = task_result.state
    meta = task_result.info or {}

    if state == "PENDING":
        return TaskStatusResponse(task_id=task_id, state="PENDING", progress=0, message="Waiting to start...")
    elif state == "PROGRESS":
        return TaskStatusResponse(
            task_id=task_id,
            state="PROGRESS",
            progress=meta.get("progress", 0),
            message=meta.get("message", "Processing..."),
        )
    elif state == "SUCCESS":
        return TaskStatusResponse(
            task_id=task_id,
            state="SUCCESS",
            progress=100,
            message="Complete",
            result=meta if isinstance(meta, dict) else {},
        )
    elif state == "FAILURE":
        return TaskStatusResponse(
            task_id=task_id,
            state="FAILURE",
            progress=0,
            message=str(meta) if meta else "Task failed",
        )
    else:
        return TaskStatusResponse(task_id=task_id, state=state, progress=0, message=str(meta))


# ── Wildcard /{resume_id} routes — must come LAST ─────────────────────────────

@router.get(
    "/{resume_id}",
    response_model=ResumeResponse,
    summary="Get a resume with parsed data",
)
async def get_resume(
    resume_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> ResumeResponse:
    """Retrieve a specific resume by ID, including all parsed entity data."""
    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    return ResumeResponse.model_validate(resume)


@router.delete(
    "/{resume_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a resume",
)
async def delete_resume(
    resume_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> None:
    """
    Delete a resume and its associated private Blob file.
    Also removes the resume embedding from pgvector.
    """
    resume = await _get_resume_or_404(db, str(resume_id), user_id)

    # Delete from Blob storage without preventing the database deletion on failure.
    try:
        delete_file(resume.s3_key)
    except Exception as e:
        logger.warning("Blob deletion failed during resume deletion", key=resume.s3_key, error=str(e))

    # Delete embedding from pgvector
    try:
        from app.services.embedding_service import embedding_service
        embedding_service.delete_resume(str(resume_id))
    except Exception as e:
        logger.warning("pgvector delete failed", resume_id=str(resume_id), error=str(e))

    await db.delete(resume)
    from app.services.analytics_service import analytics_service
    await analytics_service.invalidate_user_cache(user_id)
    logger.info("Resume deleted", resume_id=str(resume_id), user_id=user_id)


@router.get(
    "/{resume_id}/download",
    response_model=DownloadUrlResponse,
    summary="Get the authenticated download route for the original PDF",
)
async def download_resume(
    resume_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> DownloadUrlResponse:
    """Return the authenticated API route for downloading the original PDF."""
    resume = await _get_resume_or_404(db, str(resume_id), user_id)

    url = f"/resume/{resume.id}/file"
    return DownloadUrlResponse(download_url=url, expires_in=0)


@router.get("/{resume_id}/file", summary="Download the authenticated user's private resume PDF")
async def download_resume_file(
    resume_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> Response:
    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    try:
        data = download_bytes(resume.s3_key)
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not download resume",
        ) from e
    filename = quote(resume.filename or "resume.pdf")
    is_docx = (resume.filename or "").lower().endswith(".docx")
    media_type = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if is_docx
        else "application/pdf"
    )
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Cache-Control": "private, no-store",
        },
    )


@router.post(
    "/{resume_id}/tailor",
    response_model=TailorResponse,
    summary="Generate AI resume rewrite suggestions for a target job",
)
async def tailor_resume_for_job(
    resume_id: uuid.UUID,
    body: TailorRequest,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> TailorResponse:
    """
    Analyze a parsed resume against a saved job and generate a tailored summary,
    upgraded experience bullets, highlighted skills, and baseline vs projected ATS score.
    """
    from app.core.redis_client import cache_get, cache_set
    from app.models.job import Job
    from app.services.resume_tailor import resume_tailor_service

    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    if resume.status != "completed" or not resume.parsed_data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resume must finish processing before tailoring.",
        )

    job_res = await db.execute(
        select(Job).where(Job.id == str(body.job_id), Job.user_id == user_id)
    )
    job = job_res.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")

    cache_key = f"cache:tailor:{user_id}:{resume_id}:{body.job_id}"
    cached = await cache_get(cache_key)
    if isinstance(cached, dict) and cached.get("bullet_rewrites") is not None:
        return TailorResponse(**cached)

    job_parsed = job.parsed_data or {
        "title": job.title,
        "company": job.company,
        "required_skills": job.required_skills or [],
        "tech_stack": [],
        "nice_to_have_skills": [],
    }

    baseline_sim = resume_tailor_service.simulate_tailored_score(
        resume_parsed=resume.parsed_data,
        resume_text=resume.raw_text or "",
        job_parsed=job_parsed,
    )

    plan = await asyncio.to_thread(
        resume_tailor_service.generate_tailor_plan,
        resume.parsed_data,
        job_parsed,
        baseline_sim.get("missing_keywords", []),
        job.required_skills or [],
    )

    projected_sim = resume_tailor_service.simulate_tailored_score(
        resume_parsed=resume.parsed_data,
        resume_text=resume.raw_text or "",
        job_parsed=job_parsed,
        tailored_summary=plan.get("tailored_summary"),
        accepted_bullets=plan.get("bullet_rewrites"),
        added_skills=plan.get("skills_to_highlight"),
    )

    payload = {
        "resume_id": str(resume.id),
        "job_id": str(job.id),
        "job_title": job.title,
        "company": job.company,
        "baseline_score": baseline_sim["baseline_score"],
        "projected_score": projected_sim["projected_score"],
        "tailored_summary": plan.get("tailored_summary", ""),
        "bullet_rewrites": plan.get("bullet_rewrites", []),
        "skills_to_highlight": plan.get("skills_to_highlight", []),
        "matched_keywords": baseline_sim.get("matched_keywords", []),
        "missing_keywords": baseline_sim.get("missing_keywords", []),
    }

    await cache_set(cache_key, payload, ttl=900)
    return TailorResponse(**payload)


@router.post(
    "/{resume_id}/tailor/preview-score",
    response_model=TailorPreviewResponse,
    summary="Live-simulate ATS score with user-accepted resume rewrites",
)
async def preview_tailored_ats_score(
    resume_id: uuid.UUID,
    body: TailorPreviewRequest,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> TailorPreviewResponse:
    """Instant local recalculation of ATS score components as edits are toggled."""
    from app.models.job import Job
    from app.services.resume_tailor import resume_tailor_service

    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    if not resume.parsed_data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resume must finish processing before score preview.",
        )

    job_res = await db.execute(
        select(Job).where(Job.id == str(body.job_id), Job.user_id == user_id)
    )
    job = job_res.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")

    job_parsed = job.parsed_data or {
        "title": job.title,
        "company": job.company,
        "required_skills": job.required_skills or [],
        "tech_stack": [],
        "nice_to_have_skills": [],
    }

    sim = resume_tailor_service.simulate_tailored_score(
        resume_parsed=resume.parsed_data,
        resume_text=resume.raw_text or "",
        job_parsed=job_parsed,
        tailored_summary=body.tailored_summary,
        accepted_bullets=[b.model_dump() for b in body.accepted_bullets],
        added_skills=body.added_skills,
    )
    return TailorPreviewResponse(**sim)


@router.post(
    "/{resume_id}/tailor/export",
    summary="Download a tailored, ATS-ready PDF resume",
)
async def export_tailored_resume(
    resume_id: uuid.UUID,
    body: TailorExportRequest,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Generate and stream back an ATS-friendly single-column tailored PDF resume."""
    from app.services.pdf_export_service import pdf_export_service

    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    if not resume.parsed_data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resume must finish processing before export.",
        )

    pdf_bytes = pdf_export_service.build_tailored_resume_pdf(
        resume_parsed=resume.parsed_data,
        tailored_summary=body.tailored_summary,
        accepted_bullets=[b.model_dump() for b in body.accepted_bullets],
        added_skills=body.added_skills,
    )

    base_name = (resume.filename or "resume").rsplit(".", 1)[0]
    safe_filename = quote(f"{base_name}-tailored.pdf")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{safe_filename}",
            "Cache-Control": "private, no-store",
        },
    )


@router.post(
    "/{resume_id}/tailor/export-docx",
    summary="Download a tailored, editable Microsoft Word (.docx) resume",
)
async def export_tailored_resume_docx(
    resume_id: uuid.UUID,
    body: TailorExportRequest,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Generate and stream back an ATS-safe single-column tailored .docx resume."""
    from app.services.pdf_export_service import pdf_export_service

    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    if not resume.parsed_data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resume must finish processing before export.",
        )

    docx_bytes = pdf_export_service.build_tailored_resume_docx(
        resume_parsed=resume.parsed_data,
        tailored_summary=body.tailored_summary,
        accepted_bullets=[b.model_dump() for b in body.accepted_bullets],
        added_skills=body.added_skills,
    )

    base_name = (resume.filename or "resume").rsplit(".", 1)[0]
    safe_filename = quote(f"{base_name}-tailored.docx")
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{safe_filename}",
            "Cache-Control": "private, no-store",
        },
    )
