"""
SmartHire AI — Application Pipeline Tracker API Router

Endpoints:
    GET    /tracker/list       List tracked job applications + stage counts
    POST   /tracker/create     Add a job to the application pipeline (idempotent on job_id)
    PATCH  /tracker/{app_id}   Move stage or update notes / follow-up date
    DELETE /tracker/{app_id}   Remove application from pipeline
"""

import uuid
from datetime import datetime, timezone
from typing import Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user_id
from app.models.application import Application
from app.models.job import Job
from app.models.resume import Resume
from app.schemas.application import (
    ApplicationCreate,
    ApplicationResponse,
    ApplicationUpdate,
    PaginatedApplications,
)

logger = structlog.get_logger(__name__)

router = APIRouter()

PIPELINE_STAGES = ("saved", "applied", "screening", "interview", "offer", "rejected")


async def _get_app_or_404(db: AsyncSession, app_id: str, user_id: str) -> Application:
    result = await db.execute(
        select(Application).where(Application.id == app_id, Application.user_id == user_id)
    )
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    return record


@router.get(
    "/list",
    response_model=PaginatedApplications,
    summary="List tracked applications and per-stage counts",
)
async def list_applications(
    stage: Optional[str] = Query(None, pattern="^(saved|applied|screening|interview|offer|rejected)$"),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> PaginatedApplications:
    """Return the user's tracked job applications ordered by most recently updated."""
    counts_res = await db.execute(
        select(Application.stage, func.count(Application.id))
        .where(Application.user_id == user_id)
        .group_by(Application.stage)
    )
    stage_counts = {s: 0 for s in PIPELINE_STAGES}
    for row_stage, cnt in counts_res.all():
        if row_stage in stage_counts:
            stage_counts[row_stage] = int(cnt)

    query = select(Application).where(Application.user_id == user_id)
    if stage:
        query = query.where(Application.stage == stage)
    query = query.order_by(Application.updated_at.desc(), Application.created_at.desc())

    items_res = await db.execute(query)
    items = [ApplicationResponse.model_validate(a) for a in items_res.scalars().all()]

    return PaginatedApplications(
        items=items,
        total=sum(stage_counts.values()),
        stage_counts=stage_counts,
    )


@router.post(
    "/create",
    response_model=ApplicationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add or update a tracked application in the pipeline",
)
async def create_application(
    body: ApplicationCreate,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> ApplicationResponse:
    """
    Create a pipeline card for a job role. If `job_id` is already tracked by this
    user, refreshes its linked resume/ATS score cleanly instead of duplicating.
    """
    if body.job_id:
        job_ok = await db.execute(
            select(Job.id).where(Job.id == str(body.job_id), Job.user_id == user_id)
        )
        if not job_ok.scalar_one_or_none():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")

        existing_res = await db.execute(
            select(Application).where(
                Application.user_id == user_id,
                Application.job_id == str(body.job_id),
            )
        )
        existing = existing_res.scalar_one_or_none()
        if existing:
            if body.resume_id:
                existing.resume_id = body.resume_id
            if body.ats_score is not None:
                existing.ats_score = body.ats_score
            if body.job_url:
                existing.job_url = body.job_url
            await db.flush()
            await db.refresh(existing)
            return ApplicationResponse.model_validate(existing)

    if body.resume_id:
        res_ok = await db.execute(
            select(Resume.id).where(Resume.id == str(body.resume_id), Resume.user_id == user_id)
        )
        if not res_ok.scalar_one_or_none():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found")

    now = datetime.now(timezone.utc)
    record = Application(
        id=uuid.uuid4(),
        user_id=user_id,
        job_id=body.job_id,
        resume_id=body.resume_id,
        role_title=body.role_title,
        company=body.company,
        stage=body.stage,
        ats_score=body.ats_score,
        job_url=body.job_url,
        notes=body.notes,
        applied_at=now if body.stage != "saved" else None,
        next_follow_up=body.next_follow_up,
    )
    db.add(record)
    await db.flush()
    await db.refresh(record)

    logger.info("Application tracked", app_id=str(record.id), stage=record.stage, user_id=user_id)
    return ApplicationResponse.model_validate(record)


@router.patch(
    "/{app_id}",
    response_model=ApplicationResponse,
    summary="Update an application stage, notes, or follow-up date",
)
async def update_application(
    app_id: uuid.UUID,
    body: ApplicationUpdate,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> ApplicationResponse:
    """Update stage, notes, score, or follow-up metadata for a tracked application."""
    record = await _get_app_or_404(db, str(app_id), user_id)

    for field in ("role_title", "company", "ats_score", "job_url", "notes", "applied_at", "next_follow_up"):
        val = getattr(body, field)
        if val is not None:
            setattr(record, field, val)

    if body.stage is not None:
        record.stage = body.stage
        if body.stage != "saved" and record.applied_at is None:
            record.applied_at = datetime.now(timezone.utc)

    await db.flush()
    await db.refresh(record)
    return ApplicationResponse.model_validate(record)


@router.delete(
    "/{app_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a tracked application",
)
async def delete_application(
    app_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> None:
    record = await _get_app_or_404(db, str(app_id), user_id)
    await db.delete(record)
    logger.info("Application deleted", app_id=str(app_id), user_id=user_id)
