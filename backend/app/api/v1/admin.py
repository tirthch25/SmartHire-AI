"""
SmartHire AI — Admin API Router

Restricted to authenticated users with role='admin' or email in ADMIN_EMAILS.

Endpoints:
    GET   /admin/overview           Platform-wide metrics, trends, pipeline health & activity
    GET   /admin/users              Paginated users list with usage counts
    PATCH /admin/users/{user_id}    Update user role or active status
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import (
    get_effective_role,
    is_user_developer,
    require_admin,
)
from app.models.analysis import ATSAnalysis
from app.models.cover_letter import CoverLetter
from app.models.interview_session import InterviewSession
from app.models.job import Job
from app.models.resume import Resume
from app.models.user import User

logger = structlog.get_logger(__name__)

router = APIRouter()


class AdminUserUpdate(BaseModel):
    """Payload for updating a user's active status or role."""
    is_active: Optional[bool] = None
    role: Optional[Literal["user", "admin"]] = None


async def _scalar_count(db: AsyncSession, column, *filters) -> int:
    stmt = select(func.count(column))
    for cond in filters:
        stmt = stmt.where(cond)
    return int((await db.execute(stmt)).scalar() or 0)


async def _daily_counts(
    db: AsyncSession,
    model,
    cutoff: datetime,
) -> dict[str, int]:
    rows = (
        await db.execute(
            select(
                func.date(model.created_at).label("day"),
                func.count(model.id).label("cnt"),
            )
            .where(model.created_at >= cutoff)
            .group_by(func.date(model.created_at))
        )
    ).all()
    return {str(row.day): int(row.cnt) for row in rows}


@router.get(
    "/overview",
    summary="Get platform-wide analytics, trends, and recent activity",
)
async def get_admin_overview(
    days: int = Query(30, ge=7, le=365, description="Trend lookback window in days"),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return cross-user KPIs, daily trends, ATS component averages, and recent activity."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    totals = {
        "users": await _scalar_count(db, User.id),
        "active_users": await _scalar_count(db, User.id, User.is_active.is_(True)),
        "new_users_period": await _scalar_count(db, User.id, User.created_at >= cutoff),
        "resumes": await _scalar_count(db, Resume.id),
        "jobs": await _scalar_count(db, Job.id),
        "analyses": await _scalar_count(db, ATSAnalysis.id),
        "cover_letters": await _scalar_count(db, CoverLetter.id),
        "interview_sessions": await _scalar_count(db, InterviewSession.id),
    }

    # Resume pipeline status counts
    status_rows = (
        await db.execute(
            select(Resume.status, func.count(Resume.id)).group_by(Resume.status)
        )
    ).all()
    resume_statuses = {"pending": 0, "processing": 0, "completed": 0, "failed": 0}
    for st, cnt in status_rows:
        resume_statuses[st or "pending"] = int(cnt)

    # Platform ATS score averages
    score_row = (
        await db.execute(
            select(
                func.avg(ATSAnalysis.overall_score).label("avg_overall"),
                func.max(ATSAnalysis.overall_score).label("best_overall"),
                func.avg(ATSAnalysis.keyword_score).label("keyword"),
                func.avg(ATSAnalysis.formatting_score).label("formatting"),
                func.avg(ATSAnalysis.section_score).label("section"),
                func.avg(ATSAnalysis.skills_score).label("skills"),
                func.avg(ATSAnalysis.experience_score).label("experience"),
            )
        )
    ).first()
    scores = {
        "average_ats_score": round(float(score_row.avg_overall or 0), 2) if score_row else 0.0,
        "best_ats_score": round(float(score_row.best_overall or 0), 2) if score_row else 0.0,
        "component_averages": {
            "keyword_match": round(float(score_row.keyword or 0), 2) if score_row else 0.0,
            "formatting": round(float(score_row.formatting or 0), 2) if score_row else 0.0,
            "section_completeness": round(float(score_row.section or 0), 2) if score_row else 0.0,
            "skills_match": round(float(score_row.skills or 0), 2) if score_row else 0.0,
            "experience_relevance": round(float(score_row.experience or 0), 2) if score_row else 0.0,
        },
    }

    # Daily platform trends over lookback window
    user_days = await _daily_counts(db, User, cutoff)
    resume_days = await _daily_counts(db, Resume, cutoff)
    analysis_rows = (
        await db.execute(
            select(
                func.date(ATSAnalysis.created_at).label("day"),
                func.count(ATSAnalysis.id).label("cnt"),
                func.avg(ATSAnalysis.overall_score).label("avg_score"),
            )
            .where(ATSAnalysis.created_at >= cutoff)
            .group_by(func.date(ATSAnalysis.created_at))
        )
    ).all()
    analysis_map = {
        str(r.day): (int(r.cnt), round(float(r.avg_score or 0), 2))
        for r in analysis_rows
    }

    all_days = sorted(set(user_days) | set(resume_days) | set(analysis_map))
    daily_trends = [
        {
            "date": day,
            "new_users": user_days.get(day, 0),
            "resumes_uploaded": resume_days.get(day, 0),
            "ats_analyses": analysis_map.get(day, (0, 0.0))[0],
            "avg_ats_score": analysis_map.get(day, (0, 0.0))[1],
        }
        for day in all_days
    ]

    # Recent platform activity across users
    recent_events: list[dict] = []

    recent_resumes = (
        await db.execute(
            select(Resume, User.email)
            .join(User, Resume.user_id == User.id)
            .order_by(Resume.created_at.desc())
            .limit(6)
        )
    ).all()
    for resume, user_email in recent_resumes:
        recent_events.append(
            {
                "type": "resume_upload",
                "user_email": user_email,
                "description": f"Uploaded {resume.filename} ({resume.status})",
                "timestamp": resume.created_at.isoformat(),
            }
        )

    recent_analyses = (
        await db.execute(
            select(ATSAnalysis, User.email)
            .join(User, ATSAnalysis.user_id == User.id)
            .order_by(ATSAnalysis.created_at.desc())
            .limit(6)
        )
    ).all()
    for analysis, user_email in recent_analyses:
        recent_events.append(
            {
                "type": "ats_analysis",
                "user_email": user_email,
                "description": f"Scored {analysis.overall_score:.1f}/100 on ATS analysis",
                "timestamp": analysis.created_at.isoformat(),
            }
        )

    recent_events.sort(key=lambda item: item["timestamp"], reverse=True)

    return {
        "period_days": days,
        "totals": totals,
        "resume_statuses": resume_statuses,
        "scores": scores,
        "daily_trends": daily_trends,
        "recent_activity": recent_events[:10],
    }


@router.get(
    "/users",
    summary="List platform users with activity counts",
)
async def list_admin_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str = Query("", max_length=100),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return paginated users along with their resume, job, and analysis counts."""
    offset = (page - 1) * page_size
    filters = []
    if search.strip():
        term = f"%{search.strip()}%"
        filters.append(or_(User.email.ilike(term), User.full_name.ilike(term)))

    count_stmt = select(func.count(User.id))
    users_stmt = select(User).order_by(User.created_at.desc()).offset(offset).limit(page_size)
    for cond in filters:
        count_stmt = count_stmt.where(cond)
        users_stmt = users_stmt.where(cond)

    total = int((await db.execute(count_stmt)).scalar() or 0)
    users = (await db.execute(users_stmt)).scalars().all()
    user_ids = [u.id for u in users]

    async def _grouped_counts(model) -> dict[uuid.UUID, int]:
        if not user_ids:
            return {}
        rows = (
            await db.execute(
                select(model.user_id, func.count(model.id))
                .where(model.user_id.in_(user_ids))
                .group_by(model.user_id)
            )
        ).all()
        return {uid: int(cnt) for uid, cnt in rows}

    resume_counts = await _grouped_counts(Resume)
    analysis_counts = await _grouped_counts(ATSAnalysis)
    job_counts = await _grouped_counts(Job)

    items = [
        {
            "id": str(u.id),
            "email": u.email,
            "full_name": u.full_name,
            "role": get_effective_role(u),
            "is_active": u.is_active,
            "created_at": u.created_at.isoformat(),
            "resumes_count": resume_counts.get(u.id, 0),
            "analyses_count": analysis_counts.get(u.id, 0),
            "jobs_count": job_counts.get(u.id, 0),
        }
        for u in users
    ]

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.patch(
    "/users/{target_user_id}",
    summary="Update a user's active status or role",
)
async def update_admin_user(
    target_user_id: uuid.UUID,
    body: AdminUserUpdate,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Allow the developer to promote/demote admins and manage all accounts; regular admins may only toggle standard users."""
    if body.is_active is None and body.role is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide is_active and/or role to update",
        )

    result = await db.execute(select(User).where(User.id == target_user_id))
    target = result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    caller_is_developer = is_user_developer(admin)
    target_effective_role = get_effective_role(target)

    if target.id == admin.id:
        if body.is_active is False or body.role is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You cannot deactivate or demote your own account",
            )

    if target_effective_role == "developer" and target.id != admin.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Developer account cannot be modified by another admin",
        )

    if body.role is not None and not caller_is_developer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the developer can assign or remove admin privileges",
        )

    if not caller_is_developer and target_effective_role == "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the developer can modify admin accounts",
        )

    if body.is_active is not None:
        target.is_active = body.is_active
    if body.role is not None:
        target.role = body.role

    await db.flush()
    await db.refresh(target)

    logger.info(
        "Admin updated user",
        admin_id=str(admin.id),
        target_user_id=str(target.id),
        role=target.role,
        is_active=target.is_active,
    )
    return {
        "id": str(target.id),
        "email": target.email,
        "full_name": target.full_name,
        "role": get_effective_role(target),
        "is_active": target.is_active,
        "created_at": target.created_at.isoformat(),
    }
